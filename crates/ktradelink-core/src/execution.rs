//! Local simulation only. Positive fixed-point price units are supplied by the SDK.
//! Each call consumes a fresh side of a snapshot. No exchange or queue inference.
use std::cmp::Ordering;

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Side {
    Buy,
    Sell,
}

#[derive(Clone, Copy, Debug)]
pub struct Request {
    pub remaining: u64,
    pub limit: Option<u128>,
    /// Maximum gross price units for a market buy, after fee adjustment.
    pub budget: Option<u128>,
}

#[derive(Debug, Eq, PartialEq)]
pub struct Match {
    pub order: usize,
    pub level: usize,
    pub quantity: u64,
}

#[derive(Debug, Eq, PartialEq)]
pub enum MatchError {
    InvalidRequest,
    InvalidDepth,
}

/// Orders enter in acceptance order. Markets have priority, then better
/// limits, then time. A price level is shared across all orders on one side.
pub fn match_depth(
    side: Side,
    orders: &[Request],
    levels: &[(u128, u64)],
) -> Result<Vec<Match>, MatchError> {
    if levels.iter().any(|(price, _)| *price == 0)
        || levels.windows(2).any(|pair| match side {
            Side::Buy => pair[0].0 >= pair[1].0,
            Side::Sell => pair[0].0 <= pair[1].0,
        })
    {
        return Err(MatchError::InvalidDepth);
    }
    for order in orders {
        if order.remaining == 0
            || order.limit == Some(0)
            || (order.budget.is_some() != (side == Side::Buy && order.limit.is_none()))
        {
            return Err(MatchError::InvalidRequest);
        }
    }
    let mut priority: Vec<_> = orders.iter().enumerate().collect();
    priority.sort_by(|(_, a), (_, b)| match (a.limit, b.limit) {
        (None, None) => Ordering::Equal,
        (None, _) => Ordering::Less,
        (_, None) => Ordering::Greater,
        (Some(x), Some(y)) if side == Side::Buy => y.cmp(&x),
        (Some(x), Some(y)) => x.cmp(&y),
    });
    let mut fills = Vec::new();
    let mut level = 0;
    let mut taken = 0;
    for (index, order) in priority {
        let mut left = order.remaining;
        let mut budget = order.budget;
        while left != 0 && level < levels.len() {
            let (price, depth) = levels[level];
            if taken == depth {
                level += 1;
                taken = 0;
                continue;
            }
            if order.limit.is_some_and(|limit| match side {
                Side::Buy => price > limit,
                Side::Sell => price < limit,
            }) {
                break;
            }
            let mut quantity = left.min(depth - taken);
            if let Some(funds) = budget.as_mut() {
                let affordable = *funds / price;
                if affordable == 0 {
                    break;
                }
                quantity = u128::from(quantity).min(affordable) as u64;
                // The quotient cap proves this product is <= the current budget.
                *funds -= price * u128::from(quantity);
            }
            fills.push(Match {
                order: index,
                level,
                quantity,
            });
            taken += quantity;
            left -= quantity;
        }
    }
    Ok(fills)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn limit(price: u128, remaining: u64) -> Request {
        Request {
            remaining,
            limit: Some(price),
            budget: None,
        }
    }

    #[test]
    fn shared_depth_market_then_price_then_time() {
        let orders = [
            limit(101, 3),
            limit(102, 2),
            limit(102, 1),
            Request {
                remaining: 3,
                limit: None,
                budget: Some(201),
            },
        ];
        let fills =
            match_depth(Side::Buy, &orders, &[(99, 0), (100, 1), (101, 2), (102, 2)]).unwrap();
        assert_eq!(
            fills,
            [
                Match {
                    order: 3,
                    level: 1,
                    quantity: 1
                },
                Match {
                    order: 3,
                    level: 2,
                    quantity: 1
                },
                Match {
                    order: 1,
                    level: 2,
                    quantity: 1
                },
                Match {
                    order: 1,
                    level: 3,
                    quantity: 1
                },
                Match {
                    order: 2,
                    level: 3,
                    quantity: 1
                },
            ]
        );
    }

    #[test]
    fn lower_offer_wins_and_cannot_sell_through_limit() {
        let fills = match_depth(
            Side::Sell,
            &[limit(11, 1), limit(10, 4)],
            &[(11, 2), (9, 4)],
        )
        .unwrap();
        assert_eq!(
            fills,
            [Match {
                order: 1,
                level: 0,
                quantity: 2
            }]
        );
    }

    #[test]
    fn unaffordable_market_does_not_remove_depth() {
        let buy = Request {
            remaining: u64::MAX,
            limit: None,
            budget: Some(u128::MAX),
        };
        let orders = [
            Request {
                budget: Some(0),
                ..buy
            },
            buy,
            limit(u128::MAX, u64::MAX),
        ];
        let fills = match_depth(Side::Buy, &orders, &[(u128::MAX, u64::MAX)]).unwrap();
        assert_eq!(fills[0].quantity, 1);
        assert_eq!(fills[1].quantity, u64::MAX - 1);
    }

    #[test]
    fn fail_closed_before_matching() {
        assert_eq!(
            match_depth(Side::Buy, &[limit(1, 0)], &[]),
            Err(MatchError::InvalidRequest)
        );
        let market = Request {
            remaining: 1,
            limit: None,
            budget: None,
        };
        assert_eq!(
            match_depth(Side::Buy, &[market], &[]),
            Err(MatchError::InvalidRequest)
        );
        assert_eq!(match_depth(Side::Sell, &[market], &[]), Ok(vec![]));
        for bad in [vec![(0, 1)], vec![(10, 1), (11, 1)], vec![(3, 1), (3, 2)]] {
            assert_eq!(
                match_depth(Side::Sell, &[market], &bad),
                Err(MatchError::InvalidDepth)
            );
        }
    }
}
