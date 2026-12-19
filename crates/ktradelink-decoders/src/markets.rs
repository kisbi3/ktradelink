//! Toss ListedStock rows. The listing market is request context.

use super::{error, object, required_str, DecodeError, DecodeKind, StrictJson, MAX_JSON_BYTES};

#[derive(Debug)]
pub struct Listing {
    pub symbol: String,
    pub name: String,
    pub security_type: String,
    pub common: bool,
    pub isin: String,
}

pub fn decode_toss_markets(payload: &str) -> Result<Vec<Listing>, DecodeError> {
    if payload.len() > MAX_JSON_BYTES {
        return Err(error("payload", DecodeKind::OversizedInput));
    }
    let StrictJson(raw) = serde_json::from_str::<StrictJson>(payload)
        .map_err(|_| error("payload", DecodeKind::InvalidJson))?;
    let root = object(&raw, "payload")?;
    if root.contains_key("error") {
        return Err(error("error", DecodeKind::SourceStatus));
    }
    let rows = root
        .get("result")
        .and_then(|v| v.as_array())
        .ok_or_else(|| error("result", DecodeKind::InvalidEnvelope))?;
    let mut listings: Vec<Listing> = Vec::with_capacity(rows.len());
    for item in rows {
        let row = object(item, "result")?;
        let symbol = required_str(row, "symbol")?;
        if symbol.len() != 6
            || !symbol
                .bytes()
                .all(|b| b.is_ascii_uppercase() || b.is_ascii_digit())
            || listings
                .last()
                .is_some_and(|last| last.symbol.as_str() >= symbol)
        {
            return Err(error("symbol", DecodeKind::AmbiguousSymbol));
        }
        let common = row
            .get("isCommonShare")
            .and_then(|v| v.as_bool())
            .ok_or_else(|| error("isCommonShare", DecodeKind::InvalidField))?;
        listings.push(Listing {
            symbol: symbol.into(),
            name: required_str(row, "name")?.into(),
            security_type: required_str(row, "securityType")?.into(),
            common,
            isin: required_str(row, "isinCode")?.into(),
        });
    }
    Ok(listings)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ordered_unique_domestic_listings() {
        let row = r#"{"symbol":"0101N0","name":"가상","securityType":"ETF","isCommonShare":false,"isinCode":"KR0000000000"}"#;
        let one = format!(r#"{{"result":[{row}]}}"#);
        assert!(!decode_toss_markets(&one).unwrap()[0].common);
        assert!(decode_toss_markets(&one.replace("false", "0")).is_err());
        assert!(decode_toss_markets(&one.replace("0101N0", "0101n0")).is_err());
        assert!(decode_toss_markets(&format!(r#"{{"result":[{row},{row}]}}"#)).is_err());
        assert!(decode_toss_markets(r#"{"result":[],"error":null}"#).is_err());
        assert!(decode_toss_markets(r#"{"result":[],"result":[]}"#).is_err());
    }
}
