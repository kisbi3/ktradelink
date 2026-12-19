//! Private, typed boundary for offline book matching. No Python floats.
use ktradelink_core::execution::{match_depth, Request, Side};
use pyo3::exceptions::{PyTypeError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::{PyInt, PyTuple};

fn units(value: &Bound<'_, PyAny>) -> PyResult<u128> {
    if !value.is_exact_instance_of::<PyInt>() {
        return Err(PyTypeError::new_err("expected integer units"));
    }
    value
        .extract::<u128>()
        .map_err(|_| PyValueError::new_err("invalid units"))
}

fn optional(value: &Bound<'_, PyAny>) -> PyResult<Option<u128>> {
    if value.is_none() {
        Ok(None)
    } else {
        units(value).map(Some)
    }
}

fn shares(value: &Bound<'_, PyAny>) -> PyResult<u64> {
    u64::try_from(units(value)?).map_err(|_| PyValueError::new_err("invalid shares"))
}

#[pyfunction]
pub(crate) fn _match_depth(
    side: &str,
    orders: &Bound<'_, PyTuple>,
    levels: &Bound<'_, PyTuple>,
) -> PyResult<Vec<(usize, usize, u64)>> {
    let side = match side {
        "buy" => Side::Buy,
        "sell" => Side::Sell,
        _ => return Err(PyValueError::new_err("invalid simulation side")),
    };
    let mut requests = Vec::with_capacity(orders.len());
    for row in orders.iter() {
        let row = row.cast::<PyTuple>()?;
        if row.len() != 3 {
            return Err(PyValueError::new_err("invalid order shape"));
        }
        requests.push(Request {
            remaining: shares(&row.get_item(0)?)?,
            limit: optional(&row.get_item(1)?)?,
            budget: optional(&row.get_item(2)?)?,
        });
    }
    let mut depth = Vec::with_capacity(levels.len());
    for row in levels.iter() {
        let row = row.cast::<PyTuple>()?;
        if row.len() != 2 {
            return Err(PyValueError::new_err("invalid level shape"));
        }
        depth.push((units(&row.get_item(0)?)?, shares(&row.get_item(1)?)?));
    }
    let matches = match_depth(side, &requests, &depth)
        .map_err(|_| PyValueError::new_err("invalid simulation orders or depth"))?;
    Ok(matches
        .into_iter()
        .map(|m| (m.order, m.level, m.quantity))
        .collect())
}
