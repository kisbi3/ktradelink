//! Thin Python boundary. Existing Python Ticker remains the final public model.
use ktradelink_core::{
    Adjustment, BookLevel, CoreCandle, CoreError, CoreOrderBook, CoreTicker, Price, Prices,
    TickerInput, Venue,
};
use ktradelink_decoders::{
    decode_daily_candles_candidate, decode_kiwoom_regular_daily_candidate,
    decode_order_book_candidate, decode_ticker_candidate, Broker, DecodeError,
};
use pyo3::exceptions::{PyTypeError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::{PyBool, PyDict, PyInt, PyTuple};

fn core_error(error: CoreError) -> PyErr {
    PyValueError::new_err(error.to_string())
}

fn decoder_error(error: DecodeError) -> PyErr {
    PyValueError::new_err(error.to_string())
}

fn price(value: Option<&str>, field: &'static str) -> PyResult<Option<Price>> {
    value.map(|text| Price::parse(text, field).map_err(core_error)).transpose()
}

fn integer(value: Option<&Bound<'_, PyAny>>, field: &'static str) -> PyResult<Option<u64>> {
    match value {
        None => Ok(None),
        Some(value) => {
            if value.is_instance_of::<PyBool>() || !value.is_instance_of::<PyInt>() {
                return Err(PyTypeError::new_err(format!("{field} must be int or None, not bool")));
            }
            value.extract::<u64>().map(Some).map_err(|_| {
                PyValueError::new_err(format!("{field} must fit an unsigned 64-bit integer"))
            })
        }
    }
}

/// One conversion implementation for the old normalized-value seam and ALL
/// six publisher-evidence offline candidates; do not make a replacement Ticker.
fn into_python_ticker(py: Python<'_>, quote: &CoreTicker) -> PyResult<Py<PyAny>> {
    let q = quote.input();
    // Pass the four required fields directly. Ticker supplies None for
    // absent optional fields and creates its own empty metadata mapping.
    let decimal = py.import("decimal")?.getattr("Decimal")?;
    let last = q.prices.last.as_ref().map(|p| decimal.call1((p.as_str(),))).transpose()?;
    let args = (&q.symbol, q.venue.as_str(), &q.broker, last);
    let kwargs = PyDict::new(py);
    for (field, value) in [
        ("volume", q.volume), ("timestamp", q.timestamp), ("retrieved_at", q.retrieved_at),
    ] {
        if let Some(value) = value {
            kwargs.set_item(field, value)?;
        }
    }
    if let Some(scope) = &q.scope_description {
        kwargs.set_item("scope_description", scope)?;
    }
    for (field, value) in [
        ("open", &q.prices.open), ("high", &q.prices.high),
        ("low", &q.prices.low), ("previous_close", &q.prices.previous_close),
        ("bid", &q.prices.bid), ("ask", &q.prices.ask),
    ] {
        if let Some(value) = value {
            kwargs.set_item(field, decimal.call1((value.as_str(),))?)?;
        }
    }
    // Python Ticker is the sole public value contract authority.
    let ticker = py.import("ktradelink.models")?.getattr("Ticker")?;
    Ok(ticker.call(args, (!kwargs.is_empty()).then_some(&kwargs))?.unbind())
}

#[allow(clippy::too_many_arguments)]
#[pyfunction]
#[pyo3(signature = (symbol, venue, broker, *, last=None, open=None, high=None, low=None,
    previous_close=None, bid=None, ask=None, volume=None, timestamp=None,
    retrieved_at=None, scope_description=None))]
fn _build_ticker(
    py: Python<'_>, symbol: &str, venue: &str, broker: &str,
    last: Option<&str>, open: Option<&str>, high: Option<&str>, low: Option<&str>,
    previous_close: Option<&str>, bid: Option<&str>, ask: Option<&str>,
    volume: Option<&Bound<'_, PyAny>>, timestamp: Option<&Bound<'_, PyAny>>,
    retrieved_at: Option<&Bound<'_, PyAny>>, scope_description: Option<&str>,
) -> PyResult<Py<PyAny>> {
    let input = TickerInput {
        symbol: symbol.into(), venue: Venue::parse(venue).map_err(core_error)?,
        broker: broker.into(),
        prices: Prices {
            last: price(last, "last")?, open: price(open, "open")?,
            high: price(high, "high")?, low: price(low, "low")?,
            previous_close: price(previous_close, "previous_close")?,
            bid: price(bid, "bid")?, ask: price(ask, "ask")?,
        },
        volume: integer(volume, "volume")?, timestamp: integer(timestamp, "timestamp")?,
        retrieved_at: integer(retrieved_at, "retrieved_at")?,
        scope_description: scope_description.map(str::to_owned),
    };
    let quote = CoreTicker::new(input).map_err(core_error)?;
    into_python_ticker(py, &quote)
}

/// The existing Python OrderBook/OrderBookLevel are the sole public value
/// contract; Rust only hands over already-validated text prices and ints.
fn into_python_order_book(py: Python<'_>, book: &CoreOrderBook) -> PyResult<Py<PyAny>> {
    let b = book.input();
    let models = py.import("ktradelink.models")?;
    let level_type = models.getattr("OrderBookLevel")?;
    let decimal = py.import("decimal")?.getattr("Decimal")?;
    let side = |levels: &[BookLevel]| -> PyResult<Bound<'_, PyTuple>> {
        let mut items = Vec::with_capacity(levels.len());
        for level in levels {
            let price = decimal.call1((level.price().as_str(),))?;
            items.push(level_type.call1((price, level.quantity()))?);
        }
        PyTuple::new(py, items)
    };
    let kwargs = PyDict::new(py);
    kwargs.set_item("symbol", &b.symbol)?;
    kwargs.set_item("venue", b.venue.as_str())?;
    kwargs.set_item("broker", &b.broker)?;
    kwargs.set_item("bids", side(&b.bids)?)?;
    kwargs.set_item("asks", side(&b.asks)?)?;
    kwargs.set_item("info", PyDict::new(py))?; // No upstream JSON metadata.
    kwargs.set_item("timestamp", b.timestamp)?;
    kwargs.set_item("retrieved_at", b.retrieved_at)?;
    kwargs.set_item("scope_description", b.scope_description.as_deref())?;
    Ok(models.getattr("OrderBook")?.call((), Some(&kwargs))?.unbind())
}

/// PRIVATE research tool: parse a source-shaped JSON document supplied by a
/// caller, with no evidence that the caller actually queried that broker.
/// It is NOT a published fetch_ticker adapter.
#[pyfunction]
fn _decode_ticker_candidate(
    py: Python<'_>, broker: &str, symbol: &str, venue: &str, payload: &str,
) -> PyResult<Py<PyAny>> {
    let selected = Broker::parse(broker).map_err(decoder_error)?;
    let venue = Venue::parse(venue).map_err(core_error)?;
    let quote = decode_ticker_candidate(selected, symbol, venue, payload)
        .map_err(decoder_error)?;
    into_python_ticker(py, &quote)
}

/// PRIVATE offline order-book (호가) candidate for publisher
/// shapes. Caller-supplied JSON only; NOT a published fetch_order_book.
/// `limit` must be an int (not bool) in 1..=10 (DB 1..=5) or None.
#[pyfunction]
#[pyo3(signature = (broker, symbol, venue, payload, *, limit=None))]
fn _decode_order_book_candidate(
    py: Python<'_>, broker: &str, symbol: &str, venue: &str, payload: &str,
    limit: Option<&Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    let selected = Broker::parse(broker).map_err(decoder_error)?;
    let venue = Venue::parse(venue).map_err(core_error)?;
    // A value beyond usize still exceeds the documented depth (DepthExceeded).
    let limit = integer(limit, "limit")?.map(|n| usize::try_from(n).unwrap_or(usize::MAX));
    let book = decode_order_book_candidate(selected, symbol, venue, payload, limit)
        .map_err(decoder_error)?;
    into_python_order_book(py, &book)
}


fn into_python_candles(py: Python<'_>, candles: &[CoreCandle]) -> PyResult<Py<PyAny>> {
    let models = py.import("ktradelink.models")?;
    let candle_type = models.getattr("Candle")?;
    let session_anchor = py.import("ktradelink.models.candle")?.getattr("_session_anchor")?;
    let decimal = py.import("decimal")?.getattr("Decimal")?;
    let mut items = Vec::with_capacity(candles.len());
    for candle in candles {
        let c = candle.input();
        let ts = session_anchor.call1((c.session_date.as_str(),))?;
        let kwargs = PyDict::new(py);
        kwargs.set_item("symbol", &c.symbol)?;
        kwargs.set_item("venue", c.venue.as_str())?;
        kwargs.set_item("broker", &c.broker)?;
        kwargs.set_item("timeframe", "1d")?;
        kwargs.set_item("timestamp", ts)?;
        kwargs.set_item("session_date", &c.session_date)?;
        kwargs.set_item("open", decimal.call1((c.open.as_str(),))?)?;
        kwargs.set_item("high", decimal.call1((c.high.as_str(),))?)?;
        kwargs.set_item("low", decimal.call1((c.low.as_str(),))?)?;
        kwargs.set_item("close", decimal.call1((c.close.as_str(),))?)?;
        kwargs.set_item("volume", c.volume)?;
        kwargs.set_item("adjustment", c.adjustment.as_str())?;
        kwargs.set_item("session", "regular")?;
        kwargs.set_item("info", PyDict::new(py))?;
        kwargs.set_item("complete", py.None())?;
        kwargs.set_item("source_timestamp", py.None())?;
        kwargs.set_item("retrieved_at", py.None())?;
        kwargs.set_item("scope_description", c.scope_description.as_deref())?;
        items.push(candle_type.call((), Some(&kwargs))?);
    }
    Ok(PyTuple::new(py, items)?.unbind().into_any())
}

/// PRIVATE offline daily (`1d`) candle decoder candidate for Kiwoom/LS/DB
/// publisher shapes. Caller-supplied JSON only; NOT a published fetch_ohlcv.
#[pyfunction]
fn _decode_daily_candles_candidate(
    py: Python<'_>, broker: &str, symbol: &str, venue: &str, adjustment: &str, payload: &str,
) -> PyResult<Py<PyAny>> {
    let selected = Broker::parse(broker).map_err(decoder_error)?;
    let venue = Venue::parse(venue).map_err(core_error)?;
    let adj = Adjustment::parse(adjustment).map_err(core_error)?;
    let candles = decode_daily_candles_candidate(selected, symbol, venue, adj, payload)
        .map_err(decoder_error)?;
    into_python_candles(py, &candles)
}

#[pyfunction]
fn _decode_kiwoom_regular_daily_candidate(
    py: Python<'_>, symbol: &str, venue: &str, adjustment: &str, payload: &str,
) -> PyResult<Py<PyAny>> {
    let venue = Venue::parse(venue).map_err(core_error)?;
    let adj = Adjustment::parse(adjustment).map_err(core_error)?;
    let candles = decode_kiwoom_regular_daily_candidate(symbol, venue, adj, payload)
        .map_err(decoder_error)?;
    into_python_candles(py, &candles)
}

#[pyfunction]
fn _decode_toss_markets(py: Python<'_>, market: &str, payload: &str) -> PyResult<Py<PyAny>> {
    if !matches!(market, "KOSPI" | "KOSDAQ") {
        return Err(PyValueError::new_err("market: InvalidField"));
    }
    let rows = ktradelink_decoders::decode_toss_markets(payload).map_err(decoder_error)?;
    let cls = py.import("ktradelink.models")?.getattr("Market")?;
    let mut out = Vec::with_capacity(rows.len());
    for r in rows {
        out.push(cls.call1(("toss", market, r.symbol, r.name, r.security_type, r.common, r.isin))?);
    }
    Ok(PyTuple::new(py, out)?.unbind().into_any())
}

#[pyfunction]
fn _decode_source_days(
    py: Python<'_>, broker: &str, symbol: &str, venue: &str, selector: &str, payload: &str,
) -> PyResult<Py<PyAny>> {
    let rows = ktradelink_decoders::decode_source_days(
        Broker::parse(broker).map_err(decoder_error)?, symbol,
        Venue::parse(venue).map_err(core_error)?, selector, payload,
    ).map_err(decoder_error)?;
    let cls = py.import("ktradelink._source_days")?.getattr("SourceDay")?;
    let decimal = py.import("decimal")?.getattr("Decimal")?;
    let mut out = Vec::with_capacity(rows.len());
    for row in rows {
        out.push(cls.call1((
            broker, symbol, venue, selector, row.date,
            decimal.call1((row.open.as_str(),))?, decimal.call1((row.high.as_str(),))?,
            decimal.call1((row.low.as_str(),))?, decimal.call1((row.close.as_str(),))?,
            row.volume,
        ))?);
    }
    Ok(PyTuple::new(py, out)?.unbind().into_any())
}

#[pymodule]
fn _ktradelink_native(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add("CORE_VERSION", ktradelink_core::CORE_VERSION)?;
    module.add("CONTRACT_VERSION", ktradelink_core::CONTRACT_VERSION)?;
    module.add_function(wrap_pyfunction!(_build_ticker, module)?)?;
    module.add_function(wrap_pyfunction!(_decode_ticker_candidate, module)?)?;
    module.add_function(wrap_pyfunction!(_decode_toss_markets, module)?)?;
    module.add_function(wrap_pyfunction!(_decode_source_days, module)?)?;
    module.add_function(wrap_pyfunction!(_decode_order_book_candidate, module)?)?;
    module.add_function(wrap_pyfunction!(_decode_daily_candles_candidate, module)?)?;
    module.add_function(wrap_pyfunction!(_decode_kiwoom_regular_daily_candidate, module)?)?;
    Ok(())
}
